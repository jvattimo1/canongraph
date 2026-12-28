"""PDFium is only ever used under PDFIUM_LOCK (canongraph/extract/pdfium_lock.py).

DELIBERATE-BREAK (applied, failed, restored): removing the `with PDFIUM_LOCK` in
extract/pdf.extract_pdf or in docdates/meta._pdf fails test_every_pdfium_document_is_opened_under_the_lock.
"""
import threading

import pytest

pdfium = pytest.importorskip("pypdfium2")

from canongraph.docdates import meta
from canongraph.extract import from_bytes
from canongraph.extract.pdfium_lock import PDFIUM_LOCK
from tests._pdf_synth import make_pdf


def _pdf(n=3):
    words = ["Harbor", "Aster", "Corvid", "Northwind", "Kestrel", "Brightwake"]
    return make_pdf([[(f"Section {i}: {words[i % 6]} review", 18, True, 72, 720),
                      (f"Revenue grew {10 + i}% at {words[i % 6]} in quarter {i}.", 11, False, 72, 690)]
                     for i in range(n)])


def test_every_pdfium_document_is_opened_under_the_lock(monkeypatch):
    real = pdfium.PdfDocument
    opened = []

    def guarded(*a, **k):
        opened.append(PDFIUM_LOCK._is_owned())
        return real(*a, **k)

    monkeypatch.setattr(pdfium, "PdfDocument", guarded)
    data = _pdf()
    doc = from_bytes(data, "b.pdf")
    assert "Revenue grew" in doc.text
    meta._pdf(data)
    assert opened and all(opened), opened


def test_parallel_pdf_imports_all_succeed():
    data = _pdf(6)
    errors, done = [], []

    def work():
        try:
            for _ in range(10):
                assert "Revenue grew" in from_bytes(data, "b.pdf").text
                meta._pdf(data)
            done.append(1)
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e))

    ts = [threading.Thread(target=work) for _ in range(4)]
    [t.start() for t in ts]
    [t.join(120) for t in ts]
    assert not errors and len(done) == 4, errors
