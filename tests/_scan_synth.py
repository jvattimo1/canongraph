"""Synthetic SCANNED PDFs for the OCR tests — image-only pages with no text layer.

A real scan is a picture of a page: PDFium finds zero characters on it. This builds exactly that,
without PIL or a fixture of anyone's private paper: lay the text out with `_pdf_synth.make_pdf`,
rasterise each page with PDFium (grayscale), and write a NEW PDF whose pages carry only that
bitmap as a Flate-compressed image XObject. The source sentences are returned alongside, so a test
can measure the OCR's character error rate against the truth.
"""
import zlib
from typing import List, Sequence, Tuple

from tests._pdf_synth import body_lines, make_pdf

PAGE_W, PAGE_H = 612, 792


def rasterise(pdf_bytes: bytes, scale: float = 2.5) -> List[Tuple[int, int, bytes]]:
    """Each page as (width, height, 8-bit grayscale rows) — no alpha, no padding."""
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(pdf_bytes)
    out = []
    try:
        for i in range(len(doc)):
            page = doc[i]
            bm = page.render(scale=scale, grayscale=True)
            w, h, stride = bm.width, bm.height, bm.stride
            raw = bytes(bm.buffer)
            # PDFium's grayscale bitmap is 1 byte/pixel but rows may be padded to `stride`.
            rows = b"".join(raw[r * stride:r * stride + w] for r in range(h))
            out.append((w, h, rows))
            bm.close()
            page.close()
    finally:
        doc.close()
    return out


def image_pdf(images: Sequence[Tuple[int, int, bytes]], width: float = PAGE_W,
              height: float = PAGE_H) -> bytes:
    """A PDF whose every page is ONE full-page grayscale image and nothing else."""
    objs: List[bytes] = []

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    pages_id = add(b"")                     # placeholder, filled once the kids are known
    kids = []
    for (w, h, rows) in images:
        data = zlib.compress(rows, 9)
        img = add(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace "
                  b"/DeviceGray /BitsPerComponent 8 /Filter /FlateDecode /Length %d >>\n"
                  b"stream\n" % (w, h, len(data)) + data + b"\nendstream")
        stream = f"q {width:g} 0 0 {height:g} 0 0 cm /Im0 Do Q".encode()
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(add(
            (f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {width:g} {height:g}] "
             f"/Resources << /XObject << /Im0 {img} 0 R >> >> /Contents {content} 0 R >>")
            .encode()))
    objs[pages_id - 1] = (f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] "
                          f"/Count {len(kids)} >>").encode()
    catalog = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, catalog, xref))
    return bytes(out)


# Two pages of ordinary business prose — the register a scanned contract or board pack is in.
PAGE_ONE = [
    "Harbor Logistics Board Minutes",
    "The board met on 14 March 2026 in Rotterdam.",
    "Maria Jensen was appointed Chief Financial Officer.",
    "Revenue for the quarter was 41.2 million euros.",
    "The committee approved the Antwerp warehouse lease.",
    "Next review is scheduled for the second quarter.",
]
PAGE_TWO = [
    "Operations Report",
    "Fleet utilisation reached 87 percent in February.",
    "Two new cranes were commissioned at the Delta terminal.",
    "Safety incidents fell from nine to three year on year.",
    "Pieter de Vries leads the terminal modernisation project.",
]


def scanned_pdf(pages: Sequence[Sequence[str]] = (PAGE_ONE, PAGE_TWO),
                scale: float = 2.5) -> bytes:
    """An image-only PDF of `pages` (each a list of lines; the first is set larger, as a title)."""
    laid = []
    for sentences in pages:
        title, body = sentences[0], list(sentences[1:])
        laid.append([(title, 18, True, 72, 720)] + body_lines(body, top=680, size=12, pitch=18))
    return image_pdf(rasterise(make_pdf(laid), scale=scale))


def cer(truth: str, got: str) -> float:
    """Character error rate: Levenshtein distance / len(truth), on whitespace-normalised text."""
    a = " ".join(truth.split())
    b = " ".join(got.split())
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1] / max(1, len(a))
