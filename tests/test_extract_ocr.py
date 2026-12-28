"""2.1 Track B — OCR for scans and photos (macOS Vision via the bundled `cg-ocr` helper).

Before this, a scanned PDF was refused at ingest as "found no text" — the whole class of paper
that arrives as a scan (signed contracts, board packs, receipts) could not enter a memory at all.

The tests that need Vision BUILD the real helper from `desktop/ocr/cg-ocr.swift` (cached by the
source's hash, so the ~50 s swiftc run happens once per edit) and run it for real: a mocked OCR
would only prove the plumbing, and the plumbing is the easy half. They skip where there is no
macOS or no swiftc; the "unavailable" contract is tested everywhere.
"""
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from tests import _scan_synth as scan
from canongraph.extract import from_bytes

REPO = Path(__file__).resolve().parents[1]
SWIFT_SRC = REPO / "desktop" / "ocr" / "cg-ocr.swift"


def _build_helper() -> str:
    if sys.platform != "darwin" or not shutil.which("swiftc"):
        pytest.skip("OCR needs macOS + swiftc to build the Vision helper")
    digest = hashlib.sha256(SWIFT_SRC.read_bytes()).hexdigest()[:16]
    cache = Path(os.path.expanduser("~/Library/Caches/CanonGraph/test-ocr")) / digest
    exe = cache / "cg-ocr"
    if not exe.exists():
        cache.mkdir(parents=True, exist_ok=True)
        tmp = cache / "cg-ocr.tmp"
        subprocess.run(["swiftc", "-O", "-target", f"{os.uname().machine}-apple-macos12.0",
                        "-o", str(tmp), str(SWIFT_SRC)], check=True, capture_output=True)
        os.replace(tmp, exe)
    return str(exe)


@pytest.fixture(scope="session")
def helper_exe():
    return _build_helper()


@pytest.fixture()
def helper(helper_exe, monkeypatch):
    monkeypatch.setenv("CG_OCR_HELPER", helper_exe)
    return helper_exe


@pytest.fixture(scope="session")
def scanned_pdf():
    return scan.scanned_pdf()


def _png_gray(w: int, h: int, rows: bytes) -> bytes:
    """A minimal 8-bit grayscale PNG, stdlib only."""
    raw = b"".join(b"\x00" + rows[r * w:(r + 1) * w] for r in range(h))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


# ── the fixture is what it claims to be ──────────────────────────────────────────────────────


def test_the_synthetic_scan_really_has_no_text_layer(scanned_pdf, monkeypatch):
    """Guards the guard: if the fixture accidentally kept its text layer, every OCR test below
    would pass without OCR ever running."""
    monkeypatch.setenv("CG_OCR_HELPER", "off")
    doc = from_bytes(scanned_pdf, "scan.pdf")
    assert doc.text.strip() == ""
    assert doc.meta["pages_without_text"] == 2
    assert doc.meta["ocr"]["status"] == "unavailable"


# ── Vision, for real ─────────────────────────────────────────────────────────────────────────


def test_a_scanned_pdf_is_read_page_by_page_with_low_error(helper, scanned_pdf):
    """The headline: an image-only PDF becomes text, each page's text cites its own page, and the
    character error rate against the source sentences is low.

    DELIBERATE-BREAK (applied, failed, restored): making `_ocr_empty_pages` return `(None, 0)`
    before calling the helper — the text comes back empty and the first assertion fails, i.e. the
    pre-2.1 "no text" refusal."""
    doc = from_bytes(scanned_pdf, "scan.pdf")
    assert doc.text.strip(), "OCR produced no text for a scanned PDF"
    assert doc.meta["ocr"]["status"] == "ok"
    assert doc.meta["ocr"]["page_list"] == [1, 2]
    assert doc.meta["pages_without_text"] == 0
    # The scan's images were READ, so the "unread figures" warning must not fire on it.
    assert doc.meta["assets"] == doc.meta["assets_read"] == 2

    spans = {p: doc.text[s:e] for s, e, p in doc.page_spans}
    assert set(spans) == {1, 2}
    for page, truth in ((1, scan.PAGE_ONE), (2, scan.PAGE_TWO)):
        rate = scan.cer("\n".join(truth), spans[page])
        assert rate < 0.03, f"page {page} CER {rate:.3f}: {spans[page]!r}"
    assert "Maria Jensen" in spans[1] and "Pieter de Vries" in spans[2]


def test_every_ocr_line_carries_a_box_that_points_at_its_own_text(helper, scanned_pdf):
    doc = from_bytes(scanned_pdf, "scan.pdf")
    assert len(doc.layout) >= 10
    for ln in doc.layout:
        x, y, w, h = ln["bbox"]
        assert 0 <= x <= 1 and 0 <= y <= 1 and 0 < w <= 1 and 0 < h <= 1
        assert 0 <= ln["start"] < ln["end"] <= len(doc.text)
        assert ln["page"] in (1, 2)
    # The title line sits at the top of page 1 (top-left origin: small y).
    title = next(ln for ln in doc.layout if doc.text[ln["start"]:ln["end"]].startswith("Harbor"))
    assert title["page"] == 1 and title["bbox"][1] < 0.15


def test_only_pages_without_a_text_layer_are_ocrd(helper):
    """A text layer, when present, is always the better source: a mixed PDF sends only its
    text-less page to Vision."""
    from tests._pdf_synth import body_lines, make_pdf
    text_page = make_pdf([body_lines(["The typed cover page names Alpha Corp."])])
    # Page 2 of the mixed doc is the scan's page 1 (an image). Build by rasterising page 1 only.
    img = scan.rasterise(make_pdf([[("Scanned Annex names Beta Holdings", 14, False, 72, 700)]]))
    mixed = _merge(text_page, scan.image_pdf(img))
    doc = from_bytes(mixed, "mixed.pdf")
    assert doc.meta["ocr"]["page_list"] == [2]
    spans = {p: doc.text[s:e] for s, e, p in doc.page_spans}
    assert "Alpha Corp" in spans[1] and "Beta Holdings" in spans[2]
    assert all(ln["page"] == 2 for ln in doc.layout)


def _merge(a: bytes, b: bytes) -> bytes:
    import pypdfium2 as pdfium
    out = pdfium.PdfDocument.new()
    for src in (a, b):
        d = pdfium.PdfDocument(src)
        out.import_pages(d)
    import io
    buf = io.BytesIO()
    out.save(buf)
    return buf.getvalue()


def test_a_photo_of_a_page_is_read(helper):
    from tests._pdf_synth import make_pdf
    (w, h, rows), = scan.rasterise(make_pdf(
        [[("Invoice 2231 from Northwind Traders", 16, False, 72, 700)]]), scale=2)
    doc = from_bytes(_png_gray(w, h, rows), "receipt.png")
    assert "Northwind" in doc.text
    assert doc.parser == "apple-vision"
    assert doc.page_spans == [(0, len(doc.text), 1)]
    assert doc.meta["ocr"]["status"] == "ok"


def test_ingest_file_takes_a_scan_and_keeps_its_pages_and_boxes(helper, scanned_pdf, tmp_path,
                                                                  monkeypatch):
    """Through the real write path: the scan is ADDED (not refused), its chunks cite pages, and
    the OCR boxes are stored beside the bytes for later highlighting."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    from canongraph.vault import ocr_layout
    P.create_profile("scans")
    P.set_active_profile("scans")
    S._reset_backend()
    try:
        f = tmp_path / "minutes-scan.pdf"
        f.write_bytes(scanned_pdf)
        out = S.ingest_file(str(f))
        assert out["extracted"] is True and out["stored"] is True, out
        assert out["ocr"]["status"] == "ok" and out.get("ocr_layout") is True
        assert "extraction_warnings" not in out, "the scan's images were read — no warning"
        versions = S._store().document_versions("minutes-scan.pdf")
        chunks = S._store().document_chunks(versions[-1]["document_version_id"])
        assert {c.get("page") for c in chunks} >= {1}
        saved = ocr_layout.load(S._resolved().data_dir, out["asset_id"])
        assert saved and saved["engine"] == "apple-vision" and len(saved["lines"]) >= 10
    finally:
        S._reset_backend()


# ── no OCR: a clean, machine-readable refusal ────────────────────────────────────────────────


def test_off_macos_a_scan_is_refused_as_ocr_unavailable(scanned_pdf, tmp_path, monkeypatch):
    """Non-macOS reports `ocr_unavailable` — never a crash, never a silent empty document."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("noocr")
    P.set_active_profile("noocr")
    S._reset_backend()
    try:
        f = tmp_path / "scan.pdf"
        f.write_bytes(scanned_pdf)
        out = S.ingest_file(str(f))
        assert out["extracted"] is False and out["stored"] is False
        assert out["reason_code"] == "ocr_unavailable"
        img = tmp_path / "photo.jpg"
        img.write_bytes(b"\xff\xd8\xff not really a jpeg")
        out = S.ingest_file(str(img))
        assert out["reason_code"] == "ocr_unavailable" and out["extracted"] is False
    finally:
        S._reset_backend()


def test_the_doctor_lists_image_formats_with_their_real_availability(monkeypatch):
    from canongraph.extract import extractor_status
    monkeypatch.setattr(sys, "platform", "linux")
    st = extractor_status()
    for ext in (".png", ".jpg", ".heic", ".tiff"):
        assert st[ext]["available"] is False and st[ext]["reason"] == "ocr_unavailable"


def test_a_helper_that_fails_is_reported_not_raised(tmp_path, monkeypatch, scanned_pdf):
    if sys.platform != "darwin":
        pytest.skip("the helper path is only consulted on macOS")
    bad = tmp_path / "cg-ocr"
    bad.write_text("#!/bin/sh\necho '{\"ok\":false,\"error\":\"boom\",\"reason\":\"vision_error\"}'\n"
                   "exit 2\n")
    bad.chmod(0o755)
    monkeypatch.setenv("CG_OCR_HELPER", str(bad))
    doc = from_bytes(scanned_pdf, "scan.pdf")
    assert doc.text.strip() == ""
    assert doc.meta["ocr"]["status"] == "failed" and "boom" in doc.meta["ocr"]["reason"]


def test_the_pypdf_fallback_reads_scans_too(helper, scanned_pdf, monkeypatch):
    """The reader a build WITHOUT PDFium uses. Measured: the frozen app shipped without
    pypdfium2 until 2.1 (its build venv predated the dependency), so this was the path users
    actually had — OCR on only the PDFium path would have passed every source test and still
    refused every scan in the app. The frozen smoke is what caught it.

    DELIBERATE-BREAK (applied, failed, restored): `_ocr_pypdf_pages` returning `(None, 0, {})`
    — the text comes back empty and the first assertion fails."""
    import builtins
    real_import = builtins.__import__

    def no_pdfium(name, *a, **k):
        if name.startswith("pypdfium2"):
            raise ImportError("pretend PDFium is not bundled")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_pdfium)
    doc = from_bytes(scanned_pdf, "scan.pdf")
    assert doc.parser == "pypdf"
    assert "Maria Jensen" in doc.text and "Pieter de Vries" in doc.text
    assert doc.meta["ocr"]["status"] == "ok" and doc.meta["pages_without_text"] == 0
    assert doc.meta["assets_read"] == doc.meta["assets"]
    pages = {s.page for s in doc.sections}
    assert pages == {1, 2}
    for ln in doc.layout:
        assert doc.text[ln["start"]:ln["end"]].strip()
