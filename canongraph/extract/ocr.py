"""OCR for scans and photos — Apple Vision through the bundled `cg-ocr` helper (macOS only).

WHERE IT RUNS. `desktop/ocr/cg-ocr.swift` is a tiny Swift binary (VNRecognizeTextRequest, accurate
mode, language correction on). The engine SHELLS OUT to it with the file's bytes on stdin and gets
one JSON document back: per page, the recognised lines in reading order with a confidence and a
bounding box. See the Swift file's header for why a helper binary rather than a Tauri-side service
or Python bindings: it works from every front door (app, CLI, MCP), a Vision crash cannot take the
engine down, and it packages exactly like llama-server.

WHERE THE HELPER IS FOUND, in order:
  1. `CG_OCR_HELPER` — an explicit path; the value `off` disables OCR (tests, and a user who wants
     scans refused rather than read).
  2. next to the frozen engine binary (`<engine dir>/cg-ocr`) — where `desktop/build.sh` stages it.
  3. `cg-ocr` on PATH — a developer install.

WHAT IT NEVER DOES: download anything, send anything off the machine, or open a path. Non-macOS,
or no helper, is reported as `ocr_unavailable` — the page stays empty and `ingest_file` says why,
exactly as it did before OCR existed.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from .base import ExtractedDoc

# Budget: a page of accurate-mode Vision is ~0.5-1.5 s on Apple silicon (measured 1.6 s for two
# 300-dpi letter pages including process start). The per-page allowance is generous so a loaded
# laptop does not turn a slow page into a failed document; the cap keeps a 900-page scan from
# holding an ingest open for half an hour.
_BASE_TIMEOUT_S = 30.0
_PER_PAGE_TIMEOUT_S = 20.0
MAX_OCR_PAGES = 200

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".heic", ".heif", ".tif", ".tiff")


class OcrUnavailable(Exception):
    """No OCR on this machine (not macOS, helper not bundled, or switched off). `.reason` is the
    machine-readable case; it is always reported as `ocr_unavailable` to callers."""

    def __init__(self, message: str, reason: str = "ocr_unavailable"):
        super().__init__(message)
        self.reason = reason


class OcrFailed(Exception):
    """The helper ran and could not read the file (a corrupt image, an encrypted PDF, a timeout)."""

    def __init__(self, message: str, reason: str = "ocr_failed"):
        super().__init__(message)
        self.reason = reason


@dataclass
class OcrLine:
    text: str
    conf: float
    bbox: List[float]            # [x, y, w, h], normalised 0..1, origin TOP-LEFT of the page


@dataclass
class OcrPage:
    page: int                    # 1-based
    width: int                   # rendered pixels (informational)
    height: int
    lines: List[OcrLine] = field(default_factory=list)


@dataclass
class OcrResult:
    pages: List[OcrPage]
    engine: str
    revision: Optional[int]
    skipped_pages: List[int]


def helper_path() -> Optional[str]:
    """The helper to run, or None. Pure lookup — does not execute anything."""
    explicit = os.getenv("CG_OCR_HELPER")
    if explicit is not None:
        explicit = explicit.strip()
        if explicit.lower() in ("", "off", "0", "none"):
            return None
        return explicit if os.path.isfile(explicit) and os.access(explicit, os.X_OK) else None
    if getattr(sys, "frozen", False):
        sibling = os.path.join(os.path.dirname(sys.executable), "cg-ocr")
        if os.path.isfile(sibling) and os.access(sibling, os.X_OK):
            return sibling
    return shutil.which("cg-ocr")


def status() -> Dict:
    """What `canongraph doctor` / the app can show: is OCR available here, and if not, why."""
    if sys.platform != "darwin":
        return {"available": False, "reason": "ocr_unavailable",
                "detail": "OCR uses Apple's Vision framework and is only available on macOS"}
    path = helper_path()
    if path is None:
        detail = ("OCR is switched off (CG_OCR_HELPER=off)"
                  if (os.getenv("CG_OCR_HELPER") or "").strip().lower() in ("off", "0", "none")
                  else "the OCR helper (cg-ocr) is not installed with this build")
        return {"available": False, "reason": "ocr_unavailable", "detail": detail}
    return {"available": True, "engine": "apple-vision", "helper": path}


def run(data: bytes, kind: str, pages: Optional[Sequence[int]] = None) -> OcrResult:
    """OCR `data` (`kind` = "pdf" | "image"); for a PDF, only `pages` (1-based) when given."""
    st = status()
    if not st["available"]:
        raise OcrUnavailable(st["detail"])
    wanted = sorted(set(int(p) for p in pages)) if pages else None
    args = [st["helper"], "--kind", kind, "--max-pages", str(MAX_OCR_PAGES)]
    if wanted:
        args += ["--pages", ",".join(str(p) for p in wanted)]
    n = min(len(wanted) if wanted else MAX_OCR_PAGES, MAX_OCR_PAGES) if kind == "pdf" else 4
    timeout = _BASE_TIMEOUT_S + _PER_PAGE_TIMEOUT_S * n
    try:
        proc = subprocess.run(args, input=data, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise OcrFailed(f"OCR did not finish within {int(timeout)} s", reason="ocr_timeout")
    except OSError as e:
        raise OcrUnavailable(f"the OCR helper could not be started: {e}")
    try:
        out = json.loads(proc.stdout.decode("utf-8", "replace") or "{}")
    except ValueError:
        out = {}
    if proc.returncode != 0 or not out.get("ok"):
        raise OcrFailed(out.get("error") or f"the OCR helper exited with {proc.returncode}",
                        reason=out.get("reason") or "ocr_failed")
    result_pages = []
    for p in out.get("pages") or []:
        lines = []
        for ln in p.get("lines") or []:
            text = str(ln.get("text") or "").strip()
            bbox = ln.get("bbox") or [0, 0, 0, 0]
            if text and isinstance(bbox, list) and len(bbox) == 4:
                lines.append(OcrLine(text=text, conf=float(ln.get("conf") or 0.0),
                                     bbox=[float(v) for v in bbox]))
        result_pages.append(OcrPage(page=int(p.get("page") or 0), width=int(p.get("width") or 0),
                                    height=int(p.get("height") or 0), lines=lines))
    return OcrResult(pages=result_pages, engine=out.get("engine") or "apple-vision",
                     revision=out.get("revision"),
                     skipped_pages=[int(x) for x in out.get("skipped_pages") or []])


# ── garbled text layers ──────────────────────────────────────────────────────────────────────────
# Some PDFs carry a text layer that decodes to nonsense (a broken font encoding / CID map): the page
# is "read", yet useless. Two cheap, language-light signals tell it apart from real text:
#   * the share of junk characters (U+FFFD, private-use, control, symbol soup), and
#   * the share of alphabetic words that are common function words — real English prose is ~30-45%
#     of these; a shifted or scrambled alphabet is ~0%.
# Pages with too few words to judge are never called garbled (tables, cover pages, numbers).

_STOPWORDS = frozenset(
    "the of and to in a is that for it as with was on be by are this at from or an have not which "
    "has had were but their its will all been can more also than other such these they there who "
    "would may our any if one into we you he she his her them then so no about out up what when "
    "under shall each between per".split())
_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_MIN_CHARS = 30
_MIN_WORDS = 40
GARBLED_BAD_SHARE = 0.10
GARBLED_STOPWORD_SHARE = 0.06


def _bad_char(c: str) -> bool:
    o = ord(c)
    if c == "\ufffd" or 0xE000 <= o <= 0xF8FF or 0xF0000 <= o:
        return True
    if o < 32 and c not in "\n\r\t":
        return True
    if c.isalnum() or c.isspace():
        return False
    return c not in ".,;:!?()[]{}'\"-/%$&@#*+=<>_\u2013\u2014\u2018\u2019\u201c\u201d\u2022\u00a3\u20ac\u00b0\u00a7|\\~^`"


def text_quality(text: str) -> float:
    """Higher is more like real prose: stopword share of words, minus a heavy junk-character
    penalty. Only meaningful for comparing two readings of the same page."""
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return -1.0
    bad = sum(1 for c in chars if _bad_char(c)) / len(chars)
    words = _WORD_RE.findall(text.lower())
    stop = (sum(1 for w in words if w in _STOPWORDS) / len(words)) if words else 0.0
    return stop - 3.0 * bad


def is_garbled(text: str) -> bool:
    """True when a page's text layer decodes to garbage rather than words."""
    chars = [c for c in text if not c.isspace()]
    if len(chars) < _MIN_CHARS:
        return False
    if sum(1 for c in chars if _bad_char(c)) / len(chars) >= GARBLED_BAD_SHARE:
        return True
    words = _WORD_RE.findall(text.lower())
    if len(words) < _MIN_WORDS:
        return False
    return sum(1 for w in words if w in _STOPWORDS) / len(words) < GARBLED_STOPWORD_SHARE


def ocr_is_better(ocr_text: str, layer_text: str) -> bool:
    """Keep the OCR reading only when it is clearly the more text-like of the two."""
    return bool(ocr_text.strip()) and text_quality(ocr_text) > text_quality(layer_text) + 0.05


# A page in another language, or a list of names and codes, has few common English words too. So pages
# suspected on that count alone are sampled first: when recognising them reads no better, the rest are
# left as they are. Pages whose text shows it is scrambled are always recognised.
SAMPLE_PAGES = 3
_VOWELS = set("aeiouyàáâãäåæèéêëìíîïòóôõöøœùúûüýÿąęıőűəαεηιουωάέήίόύώаеёиоуыэюяіїє")
_LOWER_WORD = re.compile(r"(?<![\w])[^\W\d_]{3,}(?![\w])")


def _scrambled(text: str) -> bool:
    """Junk characters, or many words with no vowel (a shifted alphabet). Of words in capitals only the
    longer ones count: a page of short codes is not scrambled."""
    chars = [c for c in text if not c.isspace()]
    if chars and sum(1 for c in chars if _bad_char(c)) / len(chars) >= GARBLED_BAD_SHARE:
        return True
    found = _LOWER_WORD.findall(text)
    small = [w for w in found if w.islower()]
    big = [w.lower() for w in found if w.isupper() and len(w) >= 4]
    return any(len(ws) >= 10 and sum(1 for w in ws if not _VOWELS & set(w)) / len(ws) >= 0.2
               for ws in (small, big))


def run_pdf(data: bytes, empty: Sequence[int], garbled: Sequence[int],
            layer: Dict[int, str]) -> OcrResult:
    """OCR for a PDF's pages without text (`empty`) and those whose text looks unreadable
    (`garbled`, with their text in `layer`), skipping the latter when a sample shows no gain."""
    sure = [p for p in garbled if _scrambled(layer[p])]
    maybe = [p for p in garbled if p not in sure]
    sample, rest = maybe, []
    if len(maybe) > SAMPLE_PAGES:
        sample = [maybe[i * (len(maybe) - 1) // (SAMPLE_PAGES - 1)] for i in range(SAMPLE_PAGES)]
        rest = [p for p in maybe if p not in sample]
    result = run(data, "pdf", pages=sorted([*empty, *sure, *sample]))
    if rest and any(ocr_is_better("\n".join(ln.text for ln in p.lines), layer[p.page])
                    for p in result.pages if p.page in sample):
        more = run(data, "pdf", pages=rest)
        result.pages = sorted(result.pages + more.pages, key=lambda p: p.page)
        result.skipped_pages = result.skipped_pages + more.skipped_pages
    return result


def summary(result: Optional[OcrResult], pages_ocr: Sequence[int], *, status_: str = "ok",
            reason: Optional[str] = None) -> Dict:
    """The small, bounded `extraction_meta["ocr"]` claim (the meta block is capped at 4 KB, so the
    page list is truncated and the boxes live in `ExtractedDoc.layout`, never here)."""
    out: Dict = {"status": status_}
    if reason:
        out["reason"] = reason
    if result is not None:
        confs = [ln.conf for p in result.pages for ln in p.lines]
        out.update({"engine": result.engine, "revision": result.revision,
                    "pages_ocr": len(pages_ocr), "page_list": list(pages_ocr)[:40],
                    "lines": len(confs),
                    "mean_conf": round(sum(confs) / len(confs), 3) if confs else None})
        if result.skipped_pages:
            out["pages_skipped"] = len(result.skipped_pages)
    return out


def extract_image(data: bytes, filename: str) -> ExtractedDoc:
    """A photo or scan (PNG/JPEG/HEIC/TIFF) -> its recognised text, one page per image frame.

    Without OCR this returns an EMPTY document carrying `meta.ocr.status == "unavailable"`, so
    `ingest_file` refuses it through its ordinary "no text" branch with the machine-readable
    reason, instead of an image format being "unsupported" on one machine and readable on another.
    """
    try:
        result = run(data, "image")
    except OcrUnavailable as e:
        return ExtractedDoc(text="", parser="apple-vision", parser_version="",
                            meta={"pages": None, "ocr": summary(None, [], status_="unavailable",
                                                                reason=str(e))})
    except OcrFailed as e:
        return ExtractedDoc(text="", parser="apple-vision", parser_version="",
                            meta={"ocr": summary(None, [], status_="failed", reason=str(e))})
    parts: List[str] = []
    page_spans = []
    layout: List[Dict] = []
    length = 0
    for p in result.pages:
        if not p.lines:
            continue
        if parts:
            parts.append("\n\n")
            length += 2
        start = length
        for i, ln in enumerate(p.lines):
            if i:
                parts.append("\n")
                length += 1
            layout.append({"page": p.page, "start": length, "end": length + len(ln.text),
                           "bbox": ln.bbox, "conf": ln.conf})
            parts.append(ln.text)
            length += len(ln.text)
        page_spans.append((start, length, p.page))
    text = "".join(parts)
    if page_spans:                     # tile [0, len(text)) exactly like the PDF extractor does
        tiled, cursor = [], 0
        for s, e, pg in page_spans:
            tiled.append((cursor, e, pg))
            cursor = e
        page_spans = tiled
    pages_ocr = [p.page for p in result.pages]
    return ExtractedDoc(
        text=text, page_spans=page_spans,
        parser="apple-vision", parser_version=str(result.revision or ""),
        meta={"pages": len(result.pages), "assets": len(result.pages),
              "assets_read": len(result.pages), "ocr": summary(result, pages_ocr)},
        layout=layout)
